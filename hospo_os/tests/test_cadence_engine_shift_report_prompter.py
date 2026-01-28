from __future__ import annotations

from datetime import datetime, timezone

from hospo_os.action_hub.messaging_bindings import InMemoryChatBindingStore
from hospo_os.audit_log import InMemoryAuditLogStore
from hospo_os.auth.identity import IdentityStore
from hospo_os.cadence_engine.shift_report_flow import (
    InMemoryShiftReportSectionStore,
    InMemoryShiftReportSessionStore,
    InMemoryShiftReportStore,
    ShiftReportFlowService,
    build_shift_report_claim_callback,
)
from hospo_os.cadence_engine.shift_report_modules import MODULE_LIBRARY
from hospo_os.cadence_engine.shift_report_prompter import (
    CadencePromptRecord,
    InMemoryCadencePromptLogStore,
    run_shift_report_prompter,
)
from hospo_os.event_log import InMemoryEventLogStore
from hospo_os.telegram.client import InMemoryTelegramClient


def _cadence_config(
    *,
    enabled: bool = True,
    template_mode: str = "single",
    prompt_pin_enabled: bool = False,
) -> dict:
    return {
        "enabled": True,
        "shift_reports": {
            "enabled": enabled,
            "prompt_offset_mins": 45,
            "deadline_time_local": "02:00",
            "template_mode": template_mode,
            "prompt_pin_enabled": prompt_pin_enabled,
        },
    }


def _effective_config(service_windows: list[dict]) -> dict:
    return {"timezone": "UTC", "service_windows": service_windows}


def test_shift_report_prompter_emits_lunch_and_dinner_prompts() -> None:
    prompt_store = InMemoryCadencePromptLogStore()
    telegram = InMemoryTelegramClient()
    bindings = InMemoryChatBindingStore()
    bindings.bind(
        tenant_id="tenant-1",
        provider="telegram",
        chat_id="-100",
        site_id="site-1",
        chat_purpose="site_managers",
        created_by="system",
    )

    def effective_config_provider(_tenant_id: str, _site_id: str) -> dict:
        return _effective_config(
            [
                {"days": ["mon"], "start": "12:00", "end": "15:00", "service_name": "lunch"},
                {"days": ["mon"], "start": "18:00", "end": "22:00", "service_name": "dinner"},
            ]
        )

    def cadence_config_provider(_tenant_id: str, _site_id: str) -> dict:
        return _cadence_config()

    lunch_prompt_time = datetime(2026, 1, 26, 14, 15, tzinfo=timezone.utc)
    run_shift_report_prompter(
        tenant_id="tenant-1",
        site_id="site-1",
        telegram_client=telegram,
        chat_bindings=bindings,
        prompt_log_store=prompt_store,
        cadence_config_provider=cadence_config_provider,
        effective_config_provider=effective_config_provider,
        now_utc=lunch_prompt_time,
    )

    dinner_prompt_time = datetime(2026, 1, 26, 21, 15, tzinfo=timezone.utc)
    run_shift_report_prompter(
        tenant_id="tenant-1",
        site_id="site-1",
        telegram_client=telegram,
        chat_bindings=bindings,
        prompt_log_store=prompt_store,
        cadence_config_provider=cadence_config_provider,
        effective_config_provider=effective_config_provider,
        now_utc=dinner_prompt_time,
    )

    sent = telegram.list_sent()
    assert len(sent) == 2
    assert all(message.chat_id == "-100" for message in sent)
    assert all(message.reply_markup for message in sent)
    callback_data = [btn.callback_data for row in sent[0].reply_markup or [] for btn in row]
    assert any(item.startswith("shift_report_claim|") for item in callback_data)

    records = prompt_store.list_all()
    assert len(records) == 2
    payloads = {record.payload_json["service_name"]: record.payload_json for record in records}
    assert payloads["lunch"]["service_date"] == "2026-01-26"
    assert payloads["dinner"]["service_date"] == "2026-01-26"


def test_shift_report_prompter_respects_disabled_services() -> None:
    prompt_store = InMemoryCadencePromptLogStore()
    telegram = InMemoryTelegramClient()
    bindings = InMemoryChatBindingStore()
    bindings.bind(
        tenant_id="tenant-1",
        provider="telegram",
        chat_id="-100",
        site_id="site-1",
        chat_purpose="site_managers",
        created_by="system",
    )

    def effective_config_provider(_tenant_id: str, _site_id: str) -> dict:
        return _effective_config(
            [
                {
                    "days": ["mon"],
                    "start": "12:00",
                    "end": "15:00",
                    "service_name": "lunch",
                    "enabled": False,
                },
                {"days": ["mon"], "start": "18:00", "end": "22:00", "service_name": "dinner"},
            ]
        )

    def cadence_config_provider(_tenant_id: str, _site_id: str) -> dict:
        return _cadence_config()

    lunch_prompt_time = datetime(2026, 1, 26, 14, 15, tzinfo=timezone.utc)
    deliveries = run_shift_report_prompter(
        tenant_id="tenant-1",
        site_id="site-1",
        telegram_client=telegram,
        chat_bindings=bindings,
        prompt_log_store=prompt_store,
        cadence_config_provider=cadence_config_provider,
        effective_config_provider=effective_config_provider,
        now_utc=lunch_prompt_time,
    )
    assert deliveries == []
    assert telegram.list_sent() == []

    dinner_prompt_time = datetime(2026, 1, 26, 21, 15, tzinfo=timezone.utc)
    deliveries = run_shift_report_prompter(
        tenant_id="tenant-1",
        site_id="site-1",
        telegram_client=telegram,
        chat_bindings=bindings,
        prompt_log_store=prompt_store,
        cadence_config_provider=cadence_config_provider,
        effective_config_provider=effective_config_provider,
        now_utc=dinner_prompt_time,
    )
    assert len(deliveries) == 1
    assert telegram.list_sent()[0].chat_id == "-100"


def test_shift_report_prompter_routes_split_mode_groups() -> None:
    prompt_store = InMemoryCadencePromptLogStore()
    telegram = InMemoryTelegramClient()
    bindings = InMemoryChatBindingStore()
    bindings.bind(
        tenant_id="tenant-1",
        provider="telegram",
        chat_id="-100",
        site_id="site-1",
        chat_purpose="site_managers",
        created_by="system",
    )
    bindings.bind(
        tenant_id="tenant-1",
        provider="telegram",
        chat_id="-200",
        site_id="site-1",
        chat_purpose="boh_managers",
        created_by="system",
    )

    def effective_config_provider(_tenant_id: str, _site_id: str) -> dict:
        return _effective_config(
            [{"days": ["mon"], "start": "18:00", "end": "22:00", "service_name": "dinner"}]
        )

    def cadence_config_provider(_tenant_id: str, _site_id: str) -> dict:
        return _cadence_config(template_mode="foh_boh_split")

    prompt_time = datetime(2026, 1, 26, 21, 15, tzinfo=timezone.utc)
    deliveries = run_shift_report_prompter(
        tenant_id="tenant-1",
        site_id="site-1",
        telegram_client=telegram,
        chat_bindings=bindings,
        prompt_log_store=prompt_store,
        cadence_config_provider=cadence_config_provider,
        effective_config_provider=effective_config_provider,
        now_utc=prompt_time,
    )

    assert len(deliveries) == 2
    chats = {message.chat_id for message in telegram.list_sent()}
    assert chats == {"-100", "-200"}
    section_types = {record.payload_json["section_type"] for record in deliveries}
    assert section_types == {"foh", "boh"}
    assert all(message.reply_markup for message in telegram.list_sent())


def test_shift_report_prompter_pins_and_unpins_on_deadline() -> None:
    prompt_store = InMemoryCadencePromptLogStore()
    telegram = InMemoryTelegramClient()
    bindings = InMemoryChatBindingStore()
    bindings.bind(
        tenant_id="tenant-1",
        provider="telegram",
        chat_id="-100",
        site_id="site-1",
        chat_purpose="site_managers",
        created_by="system",
    )

    def effective_config_provider(_tenant_id: str, _site_id: str) -> dict:
        return _effective_config(
            [{"days": ["mon"], "start": "18:00", "end": "22:00", "service_name": "dinner"}]
        )

    def cadence_config_provider(_tenant_id: str, _site_id: str) -> dict:
        return _cadence_config(prompt_pin_enabled=True)

    prompt_time = datetime(2026, 1, 26, 21, 15, tzinfo=timezone.utc)
    deliveries = run_shift_report_prompter(
        tenant_id="tenant-1",
        site_id="site-1",
        telegram_client=telegram,
        chat_bindings=bindings,
        prompt_log_store=prompt_store,
        cadence_config_provider=cadence_config_provider,
        effective_config_provider=effective_config_provider,
        now_utc=prompt_time,
    )
    assert len(deliveries) == 1
    assert telegram.list_pins() == [("-100", "1")]

    after_deadline = datetime(2026, 1, 27, 3, 0, tzinfo=timezone.utc)
    deliveries = run_shift_report_prompter(
        tenant_id="tenant-1",
        site_id="site-1",
        telegram_client=telegram,
        chat_bindings=bindings,
        prompt_log_store=prompt_store,
        cadence_config_provider=cadence_config_provider,
        effective_config_provider=effective_config_provider,
        now_utc=after_deadline,
    )
    assert deliveries == []
    assert telegram.list_unpins() == [("-100", "1")]


def test_shift_report_partial_finalised_after_deadline() -> None:
    identity = IdentityStore()
    identity.issue_invite(
        token="invite-gm",
        tenant_id="tenant-1",
        roles=("GM",),
        site_ids=("site-1",),
        created_by="system",
    )
    identity.claim_invite("invite-gm", "42", "hospo-42")

    telegram = InMemoryTelegramClient()
    report_store = InMemoryShiftReportStore()
    section_store = InMemoryShiftReportSectionStore()
    session_store = InMemoryShiftReportSessionStore()
    event_store = InMemoryEventLogStore()

    def cadence_config_provider(_tenant_id: str, _site_id: str) -> dict:
        return {
            "shift_reports": {
                "enabled": True,
                "prompt_offset_mins": 45,
                "deadline_time_local": "02:00",
                "template_mode": "foh_boh_split",
                "prompt_pin_enabled": False,
                "max_modules": 7,
                "require_followups_module": True,
                "modules_library": list(MODULE_LIBRARY.keys()),
                "default_modules_selected": ["followups_actions"],
                "modules_selected": ["followups_actions"],
            },
            "circulation": {"shift_report_recipient_roles": ["GM"]},
        }

    flow = ShiftReportFlowService(
        report_store=report_store,
        section_store=section_store,
        session_store=session_store,
        telegram_client=telegram,
        identity_store=identity,
        audit_log=InMemoryAuditLogStore(),
        cadence_config_provider=cadence_config_provider,
        event_store=event_store,
    )

    callback_data = build_shift_report_claim_callback(
        site_id="site-1",
        service_date=datetime(2026, 1, 26, tzinfo=timezone.utc).date(),
        service_name="dinner",
        section_type="foh",
    )
    flow.handle_claim_callback(
        tenant_id="tenant-1",
        site_id=None,
        actor_id="42",
        chat_id="-100",
        callback_data=callback_data,
        now=datetime(2026, 1, 26, 22, 0, tzinfo=timezone.utc),
    )
    flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="start",
        now=datetime(2026, 1, 26, 22, 5, tzinfo=timezone.utc),
    )
    flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="Fix fridge",
        now=datetime(2026, 1, 26, 22, 10, tzinfo=timezone.utc),
    )
    flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="submit",
        now=datetime(2026, 1, 26, 22, 12, tzinfo=timezone.utc),
    )

    prompt_store = InMemoryCadencePromptLogStore()
    prompt_store.create(
        CadencePromptRecord(
            tenant_id="tenant-1",
            prompt_id="prompt-1",
            site_id="site-1",
            prompt_type="shift_report.claim_prompt",
            channel="telegram_group",
            sent_at=datetime(2026, 1, 26, 21, 15, tzinfo=timezone.utc),
            provider_message_id="1",
            related_record_id="shift_report:site-1:2026-01-26:dinner:foh",
            payload_json={
                "site_id": "site-1",
                "service_date": "2026-01-26",
                "service_name": "dinner",
                "deadline_utc": "2026-01-27T02:00:00+00:00",
                "chat_id": "-100",
                "pinned": False,
            },
        )
    )

    def effective_config_provider(_tenant_id: str, _site_id: str) -> dict:
        return _effective_config([])

    run_shift_report_prompter(
        tenant_id="tenant-1",
        site_id="site-1",
        telegram_client=telegram,
        chat_bindings=InMemoryChatBindingStore(),
        prompt_log_store=prompt_store,
        shift_report_flow=flow,
        cadence_config_provider=cadence_config_provider,
        effective_config_provider=effective_config_provider,
        now_utc=datetime(2026, 1, 27, 3, 0, tzinfo=timezone.utc),
    )

    report = report_store.get(
        "tenant-1",
        "shift_report:site-1:2026-01-26:dinner",
    )
    assert report is not None
    assert report.status == "submitted_partial"
    assert report.module_answers_json is not None
    assert report.module_answers_json["boh"]["missing"] is True

    missing_sections = [
        section for section in section_store.list_all() if section.status == "missing"
    ]
    assert missing_sections
    assert any("PARTIAL" in msg.text for msg in telegram.list_sent())
