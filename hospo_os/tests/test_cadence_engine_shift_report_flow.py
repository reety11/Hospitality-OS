from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Callable, Mapping

from hospo_os.audit_log import InMemoryAuditLogStore
from hospo_os.auth.identity import IdentityStore
from hospo_os.cadence_engine.shift_report_flow import (
    InMemoryShiftReportSectionStore,
    InMemoryShiftReportSessionStore,
    InMemoryShiftReportStore,
    ShiftReportFlowService,
    build_shift_report_claim_callback,
    build_shift_report_id,
)
from hospo_os.cadence_engine.shift_report_modules import (
    MODULE_LIBRARY,
    ShiftReportMetricEvidence,
    ShiftReportMetricsSnapshot,
)
from hospo_os.telegram.client import InMemoryTelegramClient


def _seed_identity(
    identity: IdentityStore,
    *,
    tenant_id: str,
    telegram_user_id: str,
    hospo_user_id: str,
    roles: tuple[str, ...],
    site_ids: tuple[str, ...],
) -> None:
    identity.issue_invite(
        token="invite-token",
        tenant_id=tenant_id,
        roles=roles,
        site_ids=site_ids,
        created_by="system",
    )
    identity.claim_invite("invite-token", telegram_user_id, hospo_user_id)


def _build_flow(
    *,
    identity: IdentityStore,
    telegram: InMemoryTelegramClient,
    report_store: InMemoryShiftReportStore | None = None,
    section_store: InMemoryShiftReportSectionStore | None = None,
    session_store: InMemoryShiftReportSessionStore | None = None,
    cadence_config_provider: Callable[[str, str], Mapping[str, Any]] | None = None,
    metrics_provider: (
        Callable[[str, str, date, str], ShiftReportMetricsSnapshot | None] | None
    ) = None,
) -> ShiftReportFlowService:
    return ShiftReportFlowService(
        report_store=report_store or InMemoryShiftReportStore(),
        section_store=section_store or InMemoryShiftReportSectionStore(),
        session_store=session_store or InMemoryShiftReportSessionStore(),
        telegram_client=telegram,
        identity_store=identity,
        audit_log=InMemoryAuditLogStore(),
        cadence_config_provider=cadence_config_provider,
        metrics_provider=metrics_provider,
    )


def test_shift_report_claim_starts_dm_and_creates_records() -> None:
    identity = IdentityStore()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-42",
        roles=("gm",),
        site_ids=("site-1",),
    )
    telegram = InMemoryTelegramClient()
    report_store = InMemoryShiftReportStore()
    section_store = InMemoryShiftReportSectionStore()
    session_store = InMemoryShiftReportSessionStore()
    flow = _build_flow(
        identity=identity,
        telegram=telegram,
        report_store=report_store,
        section_store=section_store,
        session_store=session_store,
    )

    callback_data = build_shift_report_claim_callback(
        site_id="site-1",
        service_date=date(2026, 1, 26),
        service_name="dinner",
        section_type="single",
    )
    result = flow.handle_claim_callback(
        tenant_id="tenant-1",
        site_id=None,
        actor_id="42",
        chat_id="-100",
        callback_data=callback_data,
        now=datetime(2026, 1, 26, 22, 30, tzinfo=timezone.utc),
    )

    assert result["status"] == "claimed"
    reports = report_store.list_all()
    assert len(reports) == 1
    report = reports[0]
    assert report.shift_report_id == build_shift_report_id("site-1", date(2026, 1, 26), "dinner")
    assert report.created_by_user_id == "hospo-42"

    sections = section_store.list_all()
    assert len(sections) == 1
    section = sections[0]
    assert section.status == "claimed"
    assert section.claimed_by_user_id == "hospo-42"

    dm_messages = telegram.list_sent()
    assert len(dm_messages) == 1
    assert dm_messages[0].chat_id == "42"
    assert "Reply START" in dm_messages[0].text

    assert session_store.peek("tenant-1", "42") is not None


def test_shift_report_dm_resume_after_interruption() -> None:
    identity = IdentityStore()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-42",
        roles=("gm",),
        site_ids=("site-1",),
    )
    telegram = InMemoryTelegramClient()
    report_store = InMemoryShiftReportStore()
    section_store = InMemoryShiftReportSectionStore()
    flow = _build_flow(
        identity=identity,
        telegram=telegram,
        report_store=report_store,
        section_store=section_store,
    )

    callback_data = build_shift_report_claim_callback(
        site_id="site-1",
        service_date=date(2026, 1, 26),
        service_name="lunch",
        section_type="single",
    )
    flow.handle_claim_callback(
        tenant_id="tenant-1",
        site_id=None,
        actor_id="42",
        chat_id="-100",
        callback_data=callback_data,
        now=datetime(2026, 1, 26, 15, 30, tzinfo=timezone.utc),
    )

    resumed = _build_flow(
        identity=identity,
        telegram=telegram,
        report_store=report_store,
        section_store=section_store,
        session_store=InMemoryShiftReportSessionStore(),
    )

    start_result = resumed.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="start",
        now=datetime(2026, 1, 26, 15, 35, tzinfo=timezone.utc),
    )
    assert start_result
    assert start_result["status"] == "started"

    submit_result = resumed.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="submit",
        now=datetime(2026, 1, 26, 15, 50, tzinfo=timezone.utc),
    )
    assert submit_result
    assert submit_result["status"] == "incomplete"

    report = report_store.list_all()[0]
    assert report.status == "in_progress"
    assert report.submitted_at is None


def test_shift_report_claim_idempotent_for_same_actor() -> None:
    identity = IdentityStore()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-42",
        roles=("gm",),
        site_ids=("site-1",),
    )
    telegram = InMemoryTelegramClient()
    report_store = InMemoryShiftReportStore()
    section_store = InMemoryShiftReportSectionStore()
    flow = _build_flow(
        identity=identity,
        telegram=telegram,
        report_store=report_store,
        section_store=section_store,
    )

    callback_data = build_shift_report_claim_callback(
        site_id="site-1",
        service_date=date(2026, 1, 26),
        service_name="dinner",
        section_type="single",
    )
    first = flow.handle_claim_callback(
        tenant_id="tenant-1",
        site_id=None,
        actor_id="42",
        chat_id="-100",
        callback_data=callback_data,
        now=datetime(2026, 1, 26, 22, 30, tzinfo=timezone.utc),
    )
    second = flow.handle_claim_callback(
        tenant_id="tenant-1",
        site_id=None,
        actor_id="42",
        chat_id="-100",
        callback_data=callback_data,
        now=datetime(2026, 1, 26, 22, 31, tzinfo=timezone.utc),
    )

    assert first["status"] == "claimed"
    assert second["status"] in {"already_claimed", "claimed"}
    assert len(report_store.list_all()) == 1
    assert len(section_store.list_all()) == 1


def test_claim_hold_reopens_once_without_spam() -> None:
    identity = IdentityStore()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-42",
        roles=("gm",),
        site_ids=("site-1",),
    )
    telegram = InMemoryTelegramClient()
    report_store = InMemoryShiftReportStore()
    section_store = InMemoryShiftReportSectionStore()
    session_store = InMemoryShiftReportSessionStore()
    flow = _build_flow(
        identity=identity,
        telegram=telegram,
        report_store=report_store,
        section_store=section_store,
        session_store=session_store,
    )

    report_id = build_shift_report_id("site-1", date(2026, 1, 26), "dinner")
    flow.handle_claim_callback(
        tenant_id="tenant-1",
        site_id=None,
        actor_id="42",
        chat_id="-100",
        callback_data=build_shift_report_claim_callback(
            site_id="site-1",
            service_date=date(2026, 1, 26),
            service_name="dinner",
            section_type="single",
        ),
        now=datetime(2026, 1, 26, 22, 0, tzinfo=timezone.utc),
    )

    reopened = flow.reopen_expired_claims(
        tenant_id="tenant-1",
        now=datetime(2026, 1, 26, 23, 5, tzinfo=timezone.utc),
    )
    assert reopened == 1
    section = section_store.list_all()[0]
    assert section.shift_report_id == report_id
    assert section.status == "open"
    assert section.claimed_by_user_id is None
    assert section.claim_hold_notified_at is not None

    reopened_again = flow.reopen_expired_claims(
        tenant_id="tenant-1",
        now=datetime(2026, 1, 26, 23, 10, tzinfo=timezone.utc),
    )
    assert reopened_again == 0

    messages = telegram.list_sent()
    expired_messages = [msg for msg in messages if "claim expired" in msg.text.lower()]
    assert len(expired_messages) == 1


def _cadence_module_config(modules_selected: list[str]) -> dict[str, Any]:
    return {
        "shift_reports": {
            "max_modules": 7,
            "require_followups_module": True,
            "modules_library": list(MODULE_LIBRARY.keys()),
            "default_modules_selected": modules_selected,
            "modules_selected": modules_selected,
        }
    }


def test_shift_report_module_flow_records_answers_and_evidence() -> None:
    identity = IdentityStore()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-42",
        roles=("gm",),
        site_ids=("site-1",),
    )
    telegram = InMemoryTelegramClient()
    report_store = InMemoryShiftReportStore()
    section_store = InMemoryShiftReportSectionStore()
    session_store = InMemoryShiftReportSessionStore()

    def config_provider(_tenant_id: str, _site_id: str) -> dict[str, Any]:
        return _cadence_module_config(["service_overview", "followups_actions"])

    def metrics_provider(
        _tenant_id: str,
        _site_id: str,
        _service_date: date,
        _service_name: str,
    ) -> ShiftReportMetricsSnapshot:
        as_of = datetime(2026, 1, 26, 22, 0, tzinfo=timezone.utc)
        return ShiftReportMetricsSnapshot(
            covers=120,
            sales_gbp=1450.5,
            bookings=110,
            weather="sunny",
            as_of=as_of,
            sources=(
                ShiftReportMetricEvidence(
                    metric="covers",
                    source="pos",
                    query_ref="bq://metrics/covers",
                    as_of=as_of,
                ),
            ),
        )

    flow = _build_flow(
        identity=identity,
        telegram=telegram,
        report_store=report_store,
        section_store=section_store,
        session_store=session_store,
        cadence_config_provider=config_provider,
        metrics_provider=metrics_provider,
    )

    callback_data = build_shift_report_claim_callback(
        site_id="site-1",
        service_date=date(2026, 1, 26),
        service_name="dinner",
        section_type="single",
    )
    flow.handle_claim_callback(
        tenant_id="tenant-1",
        site_id=None,
        actor_id="42",
        chat_id="-100",
        callback_data=callback_data,
        now=datetime(2026, 1, 26, 22, 30, tzinfo=timezone.utc),
    )

    start = flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="start",
        now=datetime(2026, 1, 26, 22, 31, tzinfo=timezone.utc),
    )
    assert start
    assert start["status"] == "started"
    last_message = telegram.list_sent()[-1].text
    assert "Service overview" in last_message
    assert "Covers: 120" in last_message

    flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="All good",
        attachment_gcs_uris=["gs://bucket/overview.jpg"],
        now=datetime(2026, 1, 26, 22, 32, tzinfo=timezone.utc),
    )
    section = section_store.list_all()[0]
    answers = section.module_answers_json or {}
    assert answers["service_overview"]["response_type"] == "metrics"
    assert answers["service_overview"]["response_text"] == "All good"
    assert answers["service_overview"]["attachments"] == []

    followup_prompt = telegram.list_sent()[-1].text
    assert "Follow Ups / Actions" in followup_prompt

    flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="Fix fridge\nOrder wine",
        attachment_gcs_uris=["gs://bucket/followup.pdf"],
        now=datetime(2026, 1, 26, 22, 33, tzinfo=timezone.utc),
    )
    section = section_store.list_all()[0]
    followup_answer = section.module_answers_json["followups_actions"]
    assert followup_answer["response_type"] == "actions"
    assert followup_answer["bullets"] == ["Fix fridge", "Order wine"]

    submit = flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="submit",
        now=datetime(2026, 1, 26, 22, 34, tzinfo=timezone.utc),
    )
    assert submit
    assert submit["status"] == "submitted"

    report = report_store.list_all()[0]
    bundle = report.evidence_bundle_json
    assert bundle is not None
    assert "metric_sources" in bundle
    assert "attachment_gcs_uris" in bundle
    assert "gs://bucket/followup.pdf" in bundle["attachment_gcs_uris"]


def test_shift_report_submit_requires_remaining_modules() -> None:
    identity = IdentityStore()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-42",
        roles=("gm",),
        site_ids=("site-1",),
    )
    telegram = InMemoryTelegramClient()
    report_store = InMemoryShiftReportStore()
    section_store = InMemoryShiftReportSectionStore()
    session_store = InMemoryShiftReportSessionStore()

    flow = _build_flow(
        identity=identity,
        telegram=telegram,
        report_store=report_store,
        section_store=section_store,
        session_store=session_store,
        cadence_config_provider=lambda _t, _s: _cadence_module_config(
            ["service_overview", "followups_actions"]
        ),
    )

    callback_data = build_shift_report_claim_callback(
        site_id="site-1",
        service_date=date(2026, 1, 26),
        service_name="lunch",
        section_type="single",
    )
    flow.handle_claim_callback(
        tenant_id="tenant-1",
        site_id=None,
        actor_id="42",
        chat_id="-100",
        callback_data=callback_data,
        now=datetime(2026, 1, 26, 15, 30, tzinfo=timezone.utc),
    )

    flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="start",
        now=datetime(2026, 1, 26, 15, 31, tzinfo=timezone.utc),
    )
    flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="All good",
        now=datetime(2026, 1, 26, 15, 32, tzinfo=timezone.utc),
    )

    submit = flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="submit",
        now=datetime(2026, 1, 26, 15, 33, tzinfo=timezone.utc),
    )
    assert submit
    assert submit["status"] == "incomplete"
    assert "Follow Ups / Actions" in telegram.list_sent()[-1].text
