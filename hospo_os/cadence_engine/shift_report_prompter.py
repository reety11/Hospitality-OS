from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Callable, Iterable, Mapping
from uuid import uuid4
from zoneinfo import ZoneInfo

from hospo_os.action_hub.config import get_effective_config
from hospo_os.action_hub.messaging_bindings import ChatBinding, ChatBindingStore
from hospo_os.cadence_engine.config import get_effective_cadence_config
from hospo_os.cadence_engine.shift_report_flow import (
    ShiftReportFlowService,
    build_shift_report_claim_buttons,
    build_shift_report_id,
)
from hospo_os.telegram.client import TelegramClient

DAY_INDEX = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
PROMPT_TYPE = "shift_report.claim_prompt"
PROMPT_CHANNEL = "telegram_group"
SITE_MANAGER_PURPOSES = ("site_managers", "site_managers_group")
BOH_PURPOSES = ("boh_managers", "boh_managers_group")


@dataclass(frozen=True)
class ShiftServiceWindow:
    service_name: str
    days: tuple[int, ...]
    start: time
    end: time
    enabled: bool


@dataclass(frozen=True)
class ShiftReportPromptPlan:
    tenant_id: str
    site_id: str
    service_date: date
    service_name: str
    section_type: str
    chat_id: str
    chat_purpose: str
    prompt_at_utc: datetime
    prompt_at_local: datetime
    window_start_local: time
    window_end_local: time
    deadline_utc: datetime
    deadline_local: datetime


@dataclass(frozen=True)
class CadencePromptRecord:
    tenant_id: str
    prompt_id: str
    site_id: str
    prompt_type: str
    channel: str
    sent_at: datetime
    provider_message_id: str
    related_record_id: str
    payload_json: dict[str, Any]


class CadencePromptLogStore:
    def create(self, record: CadencePromptRecord) -> CadencePromptRecord:
        raise NotImplementedError

    def update(self, record: CadencePromptRecord) -> CadencePromptRecord:
        raise NotImplementedError

    def list_all(self) -> list[CadencePromptRecord]:
        raise NotImplementedError

    def find_by_related_record(
        self,
        tenant_id: str,
        related_record_id: str,
        prompt_type: str,
    ) -> CadencePromptRecord | None:
        raise NotImplementedError


class InMemoryCadencePromptLogStore(CadencePromptLogStore):
    def __init__(self) -> None:
        self._records: dict[tuple[str, str], CadencePromptRecord] = {}
        self._related_index: dict[tuple[str, str, str], str] = {}

    def create(self, record: CadencePromptRecord) -> CadencePromptRecord:
        key = (record.tenant_id, record.prompt_id)
        self._records[key] = record
        self._related_index[(record.tenant_id, record.prompt_type, record.related_record_id)] = (
            record.prompt_id
        )
        return record

    def update(self, record: CadencePromptRecord) -> CadencePromptRecord:
        key = (record.tenant_id, record.prompt_id)
        self._records[key] = record
        self._related_index[(record.tenant_id, record.prompt_type, record.related_record_id)] = (
            record.prompt_id
        )
        return record

    def list_all(self) -> list[CadencePromptRecord]:
        return list(self._records.values())

    def find_by_related_record(
        self,
        tenant_id: str,
        related_record_id: str,
        prompt_type: str,
    ) -> CadencePromptRecord | None:
        prompt_id = self._related_index.get((tenant_id, prompt_type, related_record_id))
        if not prompt_id:
            return None
        return self._records.get((tenant_id, prompt_id))


@dataclass(frozen=True)
class PromptTarget:
    chat_id: str
    chat_purpose: str
    section_type: str


def run_shift_report_prompter(
    *,
    tenant_id: str,
    site_id: str,
    telegram_client: TelegramClient,
    chat_bindings: ChatBindingStore,
    prompt_log_store: CadencePromptLogStore,
    shift_report_flow: ShiftReportFlowService | None = None,
    cadence_config_provider: Callable[[str, str], Mapping[str, Any]] | None = None,
    effective_config_provider: Callable[[str, str], Mapping[str, Any]] | None = None,
    now_utc: datetime | None = None,
    prompt_window_mins: int = 1,
) -> list[CadencePromptRecord]:
    now = now_utc or datetime.now(timezone.utc)
    cadence_config = _resolve_cadence_config(tenant_id, site_id, cadence_config_provider)
    if not _shift_reports_enabled(cadence_config):
        _close_out_prompts_and_reports(now, prompt_log_store, telegram_client, shift_report_flow)
        return []
    effective_config = _resolve_effective_config(tenant_id, site_id, effective_config_provider)
    tz = _resolve_timezone(effective_config)
    service_windows = _service_windows_from_config(effective_config)
    if not service_windows:
        _close_out_prompts_and_reports(now, prompt_log_store, telegram_client, shift_report_flow)
        return []
    shift_reports = (
        cadence_config.get("shift_reports") if isinstance(cadence_config, Mapping) else {}
    )
    prompt_offset_mins = _int(shift_reports.get("prompt_offset_mins"), 45)
    deadline_time_local = _parse_time(shift_reports.get("deadline_time_local"), time(2, 0))
    template_mode = str(shift_reports.get("template_mode") or "single")
    pin_enabled = bool(shift_reports.get("prompt_pin_enabled", False))

    targets = _resolve_prompt_targets(chat_bindings, tenant_id, site_id, template_mode)
    if not targets:
        _close_out_prompts_and_reports(now, prompt_log_store, telegram_client, shift_report_flow)
        return []

    plans = _build_due_prompt_plans(
        tenant_id=tenant_id,
        site_id=site_id,
        now_utc=now,
        tz=tz,
        service_windows=service_windows,
        prompt_offset_mins=prompt_offset_mins,
        prompt_window_mins=prompt_window_mins,
        deadline_time_local=deadline_time_local,
        targets=targets,
    )

    deliveries: list[CadencePromptRecord] = []
    for plan in plans:
        related_record_id = _related_record_id(
            site_id=plan.site_id,
            service_date=plan.service_date,
            service_name=plan.service_name,
            section_type=plan.section_type,
        )
        existing = prompt_log_store.find_by_related_record(
            tenant_id=tenant_id,
            related_record_id=related_record_id,
            prompt_type=PROMPT_TYPE,
        )
        if existing:
            continue
        text = _build_prompt_text(plan)
        buttons = build_shift_report_claim_buttons(
            site_id=plan.site_id,
            service_date=plan.service_date,
            service_name=plan.service_name,
            section_type=plan.section_type,
        )
        outbound = telegram_client.send_message(
            chat_id=plan.chat_id,
            text=text,
            reply_markup=buttons,
        )
        payload = _build_prompt_payload(plan, prompt_offset_mins, tz)
        if pin_enabled:
            if _try_pin(telegram_client, plan.chat_id, outbound.message_id):
                payload["pinned"] = True
                payload["pinned_at"] = now.isoformat()
        record = CadencePromptRecord(
            tenant_id=tenant_id,
            prompt_id=str(uuid4()),
            site_id=site_id,
            prompt_type=PROMPT_TYPE,
            channel=PROMPT_CHANNEL,
            sent_at=now,
            provider_message_id=outbound.message_id,
            related_record_id=related_record_id,
            payload_json=payload,
        )
        prompt_log_store.create(record)
        deliveries.append(record)

    _close_out_prompts_and_reports(now, prompt_log_store, telegram_client, shift_report_flow)
    return deliveries


def unpin_shift_report_prompt(
    *,
    tenant_id: str,
    site_id: str,
    service_date: date,
    service_name: str,
    section_type: str,
    prompt_log_store: CadencePromptLogStore,
    telegram_client: TelegramClient,
    now_utc: datetime | None = None,
) -> bool:
    now = now_utc or datetime.now(timezone.utc)
    related_record_id = _related_record_id(
        site_id=site_id,
        service_date=service_date,
        service_name=service_name,
        section_type=section_type,
    )
    record = prompt_log_store.find_by_related_record(tenant_id, related_record_id, PROMPT_TYPE)
    if not record:
        return False
    payload = dict(record.payload_json or {})
    if not payload.get("pinned"):
        return False
    chat_id = payload.get("chat_id")
    if not isinstance(chat_id, str):
        return False
    if not _try_unpin(telegram_client, chat_id, record.provider_message_id):
        return False
    payload["pinned"] = False
    payload["unpinned_at"] = now.isoformat()
    updated = CadencePromptRecord(
        tenant_id=record.tenant_id,
        prompt_id=record.prompt_id,
        site_id=record.site_id,
        prompt_type=record.prompt_type,
        channel=record.channel,
        sent_at=record.sent_at,
        provider_message_id=record.provider_message_id,
        related_record_id=record.related_record_id,
        payload_json=payload,
    )
    prompt_log_store.update(updated)
    return True


def _resolve_cadence_config(
    tenant_id: str,
    site_id: str,
    provider: Callable[[str, str], Mapping[str, Any]] | None,
) -> Mapping[str, Any]:
    if provider:
        try:
            return provider(tenant_id, site_id) or {}
        except Exception:
            return {}
    return get_effective_cadence_config(tenant_id, site_id)


def _resolve_effective_config(
    tenant_id: str,
    site_id: str,
    provider: Callable[[str, str], Mapping[str, Any]] | None,
) -> Mapping[str, Any]:
    if provider:
        try:
            return provider(tenant_id, site_id) or {}
        except Exception:
            return {}
    return get_effective_config(tenant_id, site_id)


def _resolve_timezone(config: Mapping[str, Any]) -> ZoneInfo:
    tz_name = config.get("timezone") if isinstance(config, Mapping) else None
    if not tz_name:
        return ZoneInfo("UTC")
    try:
        return ZoneInfo(str(tz_name))
    except Exception:
        return ZoneInfo("UTC")


def _shift_reports_enabled(config: Mapping[str, Any]) -> bool:
    if not isinstance(config, Mapping):
        return False
    if config.get("enabled") is False:
        return False
    shift_reports = config.get("shift_reports") if isinstance(config, Mapping) else None
    if isinstance(shift_reports, Mapping) and shift_reports.get("enabled") is False:
        return False
    return True


def _service_windows_from_config(config: Mapping[str, Any]) -> tuple[ShiftServiceWindow, ...]:
    windows: list[ShiftServiceWindow] = []
    raw = config.get("service_windows") if isinstance(config, Mapping) else None
    if isinstance(raw, list):
        for idx, item in enumerate(raw):
            if not isinstance(item, Mapping):
                continue
            days_raw = item.get("days")
            if not isinstance(days_raw, list):
                continue
            day_values = [DAY_INDEX.get(str(day).lower()) for day in days_raw]
            day_values = [day for day in day_values if day is not None]
            start = _parse_time(item.get("start"), time(0, 0))
            end = _parse_time(item.get("end"), time(23, 59))
            name = _service_name(item, idx)
            enabled = _bool(item.get("enabled"), True)
            windows.append(
                ShiftServiceWindow(
                    service_name=name,
                    days=tuple(day_values),
                    start=start,
                    end=end,
                    enabled=enabled,
                )
            )
    return tuple(windows)


def _service_name(item: Mapping[str, Any], idx: int) -> str:
    for key in ("service_name", "name", "label"):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return f"service_{idx + 1}"


def _resolve_prompt_targets(
    chat_bindings: ChatBindingStore,
    tenant_id: str,
    site_id: str,
    template_mode: str,
) -> tuple[PromptTarget, ...]:
    site_binding = _find_binding(chat_bindings, tenant_id, site_id, SITE_MANAGER_PURPOSES)
    if not site_binding:
        return ()
    if template_mode == "foh_boh_split":
        boh_binding = _find_binding(chat_bindings, tenant_id, site_id, BOH_PURPOSES)
        if boh_binding:
            return (
                PromptTarget(
                    chat_id=site_binding.chat_id,
                    chat_purpose=site_binding.chat_purpose,
                    section_type="foh",
                ),
                PromptTarget(
                    chat_id=boh_binding.chat_id,
                    chat_purpose=boh_binding.chat_purpose,
                    section_type="boh",
                ),
            )
        return (
            PromptTarget(
                chat_id=site_binding.chat_id,
                chat_purpose=site_binding.chat_purpose,
                section_type="split",
            ),
        )
    return (
        PromptTarget(
            chat_id=site_binding.chat_id,
            chat_purpose=site_binding.chat_purpose,
            section_type="single",
        ),
    )


def _find_binding(
    chat_bindings: ChatBindingStore,
    tenant_id: str,
    site_id: str,
    purposes: Iterable[str],
) -> ChatBinding | None:
    purpose_set = {purpose.strip().lower() for purpose in purposes}
    for binding in chat_bindings.list_all():
        if binding.tenant_id != tenant_id:
            continue
        if binding.site_id != site_id:
            continue
        if binding.provider != "telegram":
            continue
        if binding.chat_purpose.lower() in purpose_set:
            return binding
    return None


def _build_due_prompt_plans(
    *,
    tenant_id: str,
    site_id: str,
    now_utc: datetime,
    tz: ZoneInfo,
    service_windows: Iterable[ShiftServiceWindow],
    prompt_offset_mins: int,
    prompt_window_mins: int,
    deadline_time_local: time,
    targets: Iterable[PromptTarget],
) -> list[ShiftReportPromptPlan]:
    now_local = now_utc.astimezone(tz)
    candidate_dates = {now_local.date(), (now_local - timedelta(days=1)).date()}
    due: list[ShiftReportPromptPlan] = []
    window_delta = timedelta(minutes=max(prompt_window_mins, 1))
    for service_date in candidate_dates:
        for window in service_windows:
            if not window.enabled:
                continue
            if window.days and service_date.weekday() not in window.days:
                continue
            end_local = datetime.combine(service_date, window.end, tzinfo=tz)
            if window.end <= window.start:
                end_local += timedelta(days=1)
            prompt_local = end_local - timedelta(minutes=prompt_offset_mins)
            if now_local < prompt_local or now_local >= prompt_local + window_delta:
                continue
            deadline_local = _deadline_for_service(
                service_date=service_date,
                window=window,
                deadline_time_local=deadline_time_local,
                tz=tz,
            )
            for target in targets:
                due.append(
                    ShiftReportPromptPlan(
                        tenant_id=tenant_id,
                        site_id=site_id,
                        service_date=service_date,
                        service_name=window.service_name,
                        section_type=target.section_type,
                        chat_id=target.chat_id,
                        chat_purpose=target.chat_purpose,
                        prompt_at_utc=prompt_local.astimezone(timezone.utc),
                        prompt_at_local=prompt_local,
                        window_start_local=window.start,
                        window_end_local=window.end,
                        deadline_utc=deadline_local.astimezone(timezone.utc),
                        deadline_local=deadline_local,
                    )
                )
    return due


def _deadline_for_service(
    *,
    service_date: date,
    window: ShiftServiceWindow,
    deadline_time_local: time,
    tz: ZoneInfo,
) -> datetime:
    deadline_local = datetime.combine(service_date, deadline_time_local, tzinfo=tz)
    if deadline_time_local <= window.start:
        deadline_local += timedelta(days=1)
    return deadline_local


def _build_prompt_text(plan: ShiftReportPromptPlan) -> str:
    section_label = {
        "single": "Full report",
        "split": "FOH/BOH sections",
        "foh": "FOH section",
        "boh": "BOH section",
    }.get(plan.section_type, "Shift report")
    service_label = plan.service_name
    date_label = plan.service_date.isoformat()
    return f"Shift report — {service_label} {date_label} ({section_label}). Please claim."


def _build_prompt_payload(
    plan: ShiftReportPromptPlan,
    prompt_offset_mins: int,
    tz: ZoneInfo,
) -> dict[str, Any]:
    return {
        "site_id": plan.site_id,
        "service_date": plan.service_date.isoformat(),
        "service_name": plan.service_name,
        "section_type": plan.section_type,
        "chat_id": plan.chat_id,
        "chat_purpose": plan.chat_purpose,
        "prompt_offset_mins": prompt_offset_mins,
        "prompt_at_local": plan.prompt_at_local.isoformat(),
        "prompt_at_utc": plan.prompt_at_utc.isoformat(),
        "window_start_local": plan.window_start_local.isoformat(),
        "window_end_local": plan.window_end_local.isoformat(),
        "deadline_local": plan.deadline_local.isoformat(),
        "deadline_utc": plan.deadline_utc.isoformat(),
        "timezone": str(tz),
        "pinned": False,
    }


def _related_record_id(
    *,
    site_id: str,
    service_date: date,
    service_name: str,
    section_type: str,
) -> str:
    return f"shift_report:{site_id}:{service_date.isoformat()}:{service_name}:{section_type}"


def _try_pin(telegram_client: TelegramClient, chat_id: str, message_id: str) -> bool:
    pin = getattr(telegram_client, "pin_message", None)
    if not callable(pin):
        return False
    try:
        return bool(pin(chat_id=chat_id, message_id=message_id))
    except Exception:
        return False


def _try_unpin(telegram_client: TelegramClient, chat_id: str, message_id: str) -> bool:
    unpin = getattr(telegram_client, "unpin_message", None)
    if not callable(unpin):
        return False
    try:
        return bool(unpin(chat_id=chat_id, message_id=message_id))
    except Exception:
        return False


def _unpin_expired_prompts(
    now_utc: datetime,
    prompt_log_store: CadencePromptLogStore,
    telegram_client: TelegramClient,
) -> None:
    for record in prompt_log_store.list_all():
        if record.prompt_type != PROMPT_TYPE:
            continue
        payload = record.payload_json or {}
        if not payload.get("pinned"):
            continue
        deadline_utc = _parse_datetime(payload.get("deadline_utc"))
        if not deadline_utc:
            continue
        if now_utc < deadline_utc:
            continue
        chat_id = payload.get("chat_id")
        if not isinstance(chat_id, str):
            continue
        if not _try_unpin(telegram_client, chat_id, record.provider_message_id):
            continue
        payload = dict(payload)
        payload["pinned"] = False
        payload["unpinned_at"] = now_utc.isoformat()
        updated = CadencePromptRecord(
            tenant_id=record.tenant_id,
            prompt_id=record.prompt_id,
            site_id=record.site_id,
            prompt_type=record.prompt_type,
            channel=record.channel,
            sent_at=record.sent_at,
            provider_message_id=record.provider_message_id,
            related_record_id=record.related_record_id,
            payload_json=payload,
        )
        prompt_log_store.update(updated)


def _close_out_prompts_and_reports(
    now_utc: datetime,
    prompt_log_store: CadencePromptLogStore,
    telegram_client: TelegramClient,
    shift_report_flow: ShiftReportFlowService | None,
) -> None:
    _unpin_expired_prompts(now_utc, prompt_log_store, telegram_client)
    if shift_report_flow:
        _finalize_partial_shift_reports(now_utc, prompt_log_store, shift_report_flow)


def _finalize_partial_shift_reports(
    now_utc: datetime,
    prompt_log_store: CadencePromptLogStore,
    shift_report_flow: ShiftReportFlowService,
) -> None:
    processed: set[str] = set()
    for record in prompt_log_store.list_all():
        if record.prompt_type != PROMPT_TYPE:
            continue
        payload = record.payload_json or {}
        deadline_utc = _parse_datetime(payload.get("deadline_utc"))
        if not deadline_utc or now_utc < deadline_utc:
            continue
        site_id = payload.get("site_id")
        service_name = payload.get("service_name")
        service_date = _parse_date(payload.get("service_date"))
        if not isinstance(site_id, str) or not isinstance(service_name, str) or not service_date:
            continue
        report_id = build_shift_report_id(site_id, service_date, service_name)
        if report_id in processed:
            continue
        processed.add(report_id)
        shift_report_flow.finalize_partial_submission(
            tenant_id=record.tenant_id,
            site_id=site_id,
            service_date=service_date,
            service_name=service_name,
            now=now_utc,
        )


def _parse_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _parse_date(value: Any) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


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


def _int(value: Any, default: int) -> int:
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return default
