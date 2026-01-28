from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Callable, Mapping

from hospo_os.action_hub.candidates import InMemoryCandidateStore
from hospo_os.action_hub.shift_reports import ShiftReportFollowupsService
from hospo_os.audit_log import InMemoryAuditLogStore
from hospo_os.auth.identity import IdentityStore
from hospo_os.cadence_engine.shift_report_flow import (
    InMemoryShiftReportSectionStore,
    InMemoryShiftReportSessionStore,
    InMemoryShiftReportStore,
    ShiftReportFlowService,
    VoiceAttachmentInfo,
    build_shift_report_claim_callback,
    build_shift_report_edit_callback,
    build_shift_report_id,
    build_shift_report_rerecord_callback,
)
from hospo_os.cadence_engine.shift_report_modules import (
    MODULE_LIBRARY,
    ShiftReportMetricEvidence,
    ShiftReportMetricsSnapshot,
)
from hospo_os.cadence_engine.voice_transcription import (
    TRANSCRIPTION_STATUS_COMPLETED,
    TRANSCRIPTION_STATUS_FAILED,
    InMemoryTranscriptionService,
)
from hospo_os.event_log import InMemoryEventLogStore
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
    transcription_service: Any | None = None,
    event_store: InMemoryEventLogStore | None = None,
    audit_log: InMemoryAuditLogStore | None = None,
) -> ShiftReportFlowService:
    return ShiftReportFlowService(
        report_store=report_store or InMemoryShiftReportStore(),
        section_store=section_store or InMemoryShiftReportSectionStore(),
        session_store=session_store or InMemoryShiftReportSessionStore(),
        telegram_client=telegram,
        identity_store=identity,
        audit_log=audit_log or InMemoryAuditLogStore(),
        cadence_config_provider=cadence_config_provider,
        metrics_provider=metrics_provider,
        transcription_service=transcription_service,
        event_store=event_store,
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


def test_shift_report_voice_note_submits_transcription_and_advances() -> None:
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
    transcriber = InMemoryTranscriptionService()
    audit_log = InMemoryAuditLogStore()

    flow = _build_flow(
        identity=identity,
        telegram=telegram,
        report_store=report_store,
        section_store=section_store,
        session_store=session_store,
        cadence_config_provider=lambda _t, _s: _cadence_module_config(
            ["ops_issues", "followups_actions"]
        ),
        transcription_service=transcriber,
        audit_log=audit_log,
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
    flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="start",
        now=datetime(2026, 1, 26, 22, 31, tzinfo=timezone.utc),
    )

    voice_uri = "gs://raw-bucket/voice-1"
    result = flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text=None,
        voice_attachment_gcs_uris=[voice_uri],
        now=datetime(2026, 1, 26, 22, 32, tzinfo=timezone.utc),
    )
    assert result
    assert result["status"] == "voice_answered"

    section = section_store.list_all()[0]
    answer = section.module_answers_json["ops_issues"]
    assert answer["response_mode"] == "voice"
    assert answer["audio_gcs_uri"] == voice_uri
    assert answer["transcription_status"] == "pending"

    audio_refs = section.audio_refs_json or {}
    assert "ops_issues" in audio_refs

    session = session_store.peek("tenant-1", "42")
    assert session is not None
    assert session.module_index == 1
    assert any(
        entry.action == "cadence_voice_clip" and entry.status == "accepted"
        for entry in audit_log.list_all()
    )


def test_shift_report_voice_note_rejects_long_clip_and_logs_metering() -> None:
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
    transcriber = InMemoryTranscriptionService()
    audit_log = InMemoryAuditLogStore()

    def config_provider(_tenant_id: str, _site_id: str) -> dict[str, Any]:
        config = _cadence_module_config(["ops_issues", "followups_actions"])
        config["shift_reports"]["voice"] = {
            "enabled": True,
            "allow_rerecord": True,
            "max_rerecords_per_module": 1,
            "stt_timeout_seconds": 60,
            "max_single_clip_seconds": 5,
        }
        return config

    flow = _build_flow(
        identity=identity,
        telegram=telegram,
        report_store=report_store,
        section_store=section_store,
        session_store=session_store,
        cadence_config_provider=config_provider,
        transcription_service=transcriber,
        audit_log=audit_log,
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
    flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="start",
        now=datetime(2026, 1, 26, 22, 31, tzinfo=timezone.utc),
    )

    voice_uri = "gs://raw-bucket/voice-too-long"
    result = flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text=None,
        voice_attachment_gcs_uris=[voice_uri],
        voice_attachment_metadata=[
            VoiceAttachmentInfo(gs_uri=voice_uri, duration_seconds=12, file_size=2048)
        ],
        now=datetime(2026, 1, 26, 22, 32, tzinfo=timezone.utc),
    )
    assert result
    assert result["status"] == "voice_too_long"
    assert transcriber.list_jobs() == []
    assert any(
        "Max is 5s" in message.text and "re-record" in message.text.lower()
        for message in telegram.list_sent()
    )
    assert any(
        entry.action == "cadence_voice_clip" and entry.status == "rejected"
        for entry in audit_log.list_all()
    )


def test_shift_report_voice_transcription_completion_updates_answer() -> None:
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
    transcriber = InMemoryTranscriptionService()

    flow = _build_flow(
        identity=identity,
        telegram=telegram,
        report_store=report_store,
        section_store=section_store,
        cadence_config_provider=lambda _t, _s: _cadence_module_config(
            ["ops_issues", "followups_actions"]
        ),
        transcription_service=transcriber,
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
    flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="start",
        now=datetime(2026, 1, 26, 22, 31, tzinfo=timezone.utc),
    )
    flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text=None,
        voice_attachment_gcs_uris=["gs://raw-bucket/voice-2"],
        now=datetime(2026, 1, 26, 22, 32, tzinfo=timezone.utc),
    )

    section = section_store.list_all()[0]
    answer = section.module_answers_json["ops_issues"]
    job_id = answer["transcription_job_id"]
    transcriber.complete_job(job_id, "All good")

    flow.handle_voice_transcription_result(
        tenant_id="tenant-1",
        shift_report_id=section.shift_report_id,
        section_id=section.section_id,
        module_id="ops_issues",
        job_id=job_id,
        status=TRANSCRIPTION_STATUS_COMPLETED,
        transcript="All good",
        now=datetime(2026, 1, 26, 22, 33, tzinfo=timezone.utc),
    )

    updated = section_store.list_all()[0].module_answers_json["ops_issues"]
    assert updated["response_text"] == "All good"
    assert updated["transcription_status"] == TRANSCRIPTION_STATUS_COMPLETED


def test_shift_report_voice_transcription_failure_prompts_typed_fallback() -> None:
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
    transcriber = InMemoryTranscriptionService()

    flow = _build_flow(
        identity=identity,
        telegram=telegram,
        report_store=report_store,
        section_store=section_store,
        cadence_config_provider=lambda _t, _s: _cadence_module_config(
            ["ops_issues", "followups_actions"]
        ),
        transcription_service=transcriber,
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
    flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="start",
        now=datetime(2026, 1, 26, 22, 31, tzinfo=timezone.utc),
    )
    flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text=None,
        voice_attachment_gcs_uris=["gs://raw-bucket/voice-3"],
        now=datetime(2026, 1, 26, 22, 32, tzinfo=timezone.utc),
    )
    section = section_store.list_all()[0]
    answer = section.module_answers_json["ops_issues"]
    job_id = answer["transcription_job_id"]

    flow.handle_voice_transcription_result(
        tenant_id="tenant-1",
        shift_report_id=section.shift_report_id,
        section_id=section.section_id,
        module_id="ops_issues",
        job_id=job_id,
        status=TRANSCRIPTION_STATUS_FAILED,
        error="timeout",
        now=datetime(2026, 1, 26, 22, 33, tzinfo=timezone.utc),
    )

    assert any(
        "Voice transcription is currently unavailable" in msg.text for msg in telegram.list_sent()
    )

    flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="Typed fallback",
        now=datetime(2026, 1, 26, 22, 34, tzinfo=timezone.utc),
    )

    updated = section_store.list_all()[0].module_answers_json["ops_issues"]
    assert updated["response_text"] == "Typed fallback"


def test_shift_report_voice_rerecord_limited_to_one() -> None:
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
    transcriber = InMemoryTranscriptionService()

    def config_provider(_tenant_id: str, _site_id: str) -> dict[str, Any]:
        config = _cadence_module_config(["ops_issues", "followups_actions"])
        config["shift_reports"]["voice"] = {
            "enabled": True,
            "allow_rerecord": True,
            "max_rerecords_per_module": 1,
            "stt_timeout_seconds": 60,
        }
        return config

    flow = _build_flow(
        identity=identity,
        telegram=telegram,
        report_store=report_store,
        section_store=section_store,
        cadence_config_provider=config_provider,
        transcription_service=transcriber,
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
    flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="start",
        now=datetime(2026, 1, 26, 22, 31, tzinfo=timezone.utc),
    )
    flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text=None,
        voice_attachment_gcs_uris=["gs://raw-bucket/voice-4"],
        now=datetime(2026, 1, 26, 22, 32, tzinfo=timezone.utc),
    )

    section = section_store.list_all()[0]
    rerecord_callback = build_shift_report_rerecord_callback(
        shift_report_id=section.shift_report_id,
        section_id=section.section_id,
        module_id="ops_issues",
    )
    rerecord = flow.handle_rerecord_callback(
        tenant_id="tenant-1",
        actor_id="42",
        callback_data=rerecord_callback,
        now=datetime(2026, 1, 26, 22, 33, tzinfo=timezone.utc),
    )
    assert rerecord["status"] == "rerecord_prompted"

    flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text=None,
        voice_attachment_gcs_uris=["gs://raw-bucket/voice-5"],
        now=datetime(2026, 1, 26, 22, 34, tzinfo=timezone.utc),
    )

    updated_audio = section_store.list_all()[0].audio_refs_json["ops_issues"]
    assert updated_audio["gcs_uri"] == "gs://raw-bucket/voice-5"
    assert updated_audio["rerecords_used"] == 1

    denied = flow.handle_rerecord_callback(
        tenant_id="tenant-1",
        actor_id="42",
        callback_data=rerecord_callback,
        now=datetime(2026, 1, 26, 22, 35, tzinfo=timezone.utc),
    )
    assert denied["status"] == "denied"
    assert denied["reason"] == "rerecord_limit"


def test_shift_report_final_review_includes_edit_buttons() -> None:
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
    flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="start",
        now=datetime(2026, 1, 26, 22, 31, tzinfo=timezone.utc),
    )
    flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="All good",
        now=datetime(2026, 1, 26, 22, 32, tzinfo=timezone.utc),
    )
    flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="Fix fridge\nOrder wine",
        now=datetime(2026, 1, 26, 22, 33, tzinfo=timezone.utc),
    )

    review_message = telegram.list_sent()[-1]
    assert "Draft ready" in review_message.text
    assert "Service overview" in review_message.text
    assert "Follow Ups / Actions" in review_message.text
    buttons = review_message.reply_markup or []
    edit_callbacks = [
        button.callback_data
        for row in buttons
        for button in row
        if button.text.startswith("Edit")
    ]
    assert edit_callbacks


def test_shift_report_review_allows_edit_and_keeps_audio_evidence() -> None:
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
    transcriber = InMemoryTranscriptionService()

    flow = _build_flow(
        identity=identity,
        telegram=telegram,
        report_store=report_store,
        section_store=section_store,
        session_store=session_store,
        cadence_config_provider=lambda _t, _s: _cadence_module_config(["followups_actions"]),
        transcription_service=transcriber,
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
    flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="start",
        now=datetime(2026, 1, 26, 22, 31, tzinfo=timezone.utc),
    )
    flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text=None,
        voice_attachment_gcs_uris=["gs://raw-bucket/voice-1"],
        voice_attachment_metadata=[
            VoiceAttachmentInfo(gs_uri="gs://raw-bucket/voice-1", duration_seconds=12)
        ],
        now=datetime(2026, 1, 26, 22, 32, tzinfo=timezone.utc),
    )

    review_message = telegram.list_sent()[-1]
    buttons = review_message.reply_markup or []
    assert any(
        button.text == "Re-record" for row in buttons for button in row
    )

    report = report_store.list_all()[0]
    section = section_store.list_all()[0]
    edit_callback = build_shift_report_edit_callback(
        shift_report_id=report.shift_report_id,
        section_id=section.section_id,
        module_id="followups_actions",
    )
    edit_result = flow.handle_edit_callback(
        tenant_id="tenant-1",
        actor_id="42",
        callback_data=edit_callback,
        now=datetime(2026, 1, 26, 22, 33, tzinfo=timezone.utc),
    )
    assert edit_result["status"] == "edit_prompted"

    flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="Updated issue description",
        now=datetime(2026, 1, 26, 22, 34, tzinfo=timezone.utc),
    )
    submit = flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="submit",
        now=datetime(2026, 1, 26, 22, 35, tzinfo=timezone.utc),
    )
    assert submit
    assert submit["status"] == "submitted"

    updated_report = report_store.list_all()[0]
    answer = updated_report.module_answers_json["followups_actions"]
    assert answer["response_text"] == "Updated issue description"
    assert answer["audio_gcs_uri"] == "gs://raw-bucket/voice-1"
    bundle = updated_report.evidence_bundle_json
    assert bundle is not None
    assert "gs://raw-bucket/voice-1" in bundle["attachment_gcs_uris"]


def test_shift_report_submission_circulates_summary_and_emits_event() -> None:
    identity = IdentityStore()
    identity.issue_invite(
        token="invite-gm",
        tenant_id="tenant-1",
        roles=("GM",),
        site_ids=("site-1",),
        created_by="system",
    )
    identity.claim_invite("invite-gm", "42", "hospo-42")
    identity.issue_invite(
        token="invite-owner",
        tenant_id="tenant-1",
        roles=("Owner",),
        site_ids=("site-1",),
        created_by="system",
    )
    identity.claim_invite("invite-owner", "84", "hospo-84")

    telegram = InMemoryTelegramClient()
    report_store = InMemoryShiftReportStore()
    section_store = InMemoryShiftReportSectionStore()
    session_store = InMemoryShiftReportSessionStore()
    event_store = InMemoryEventLogStore()

    def config_provider(_tenant_id: str, _site_id: str) -> dict[str, Any]:
        config = _cadence_module_config(["service_overview", "followups_actions"])
        config["circulation"] = {"shift_report_recipient_roles": ["GM", "Owner"]}
        return config

    flow = _build_flow(
        identity=identity,
        telegram=telegram,
        report_store=report_store,
        section_store=section_store,
        session_store=session_store,
        cadence_config_provider=config_provider,
        event_store=event_store,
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
    flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="start",
        now=datetime(2026, 1, 26, 22, 31, tzinfo=timezone.utc),
    )
    flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="All good",
        now=datetime(2026, 1, 26, 22, 32, tzinfo=timezone.utc),
    )
    flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="Fix fridge\nOrder wine",
        now=datetime(2026, 1, 26, 22, 33, tzinfo=timezone.utc),
    )
    submit = flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="submit",
        now=datetime(2026, 1, 26, 22, 34, tzinfo=timezone.utc),
    )
    assert submit
    assert submit["status"] == "submitted"

    messages = telegram.list_sent()
    assert any(message.chat_id == "84" and "Shift report" in message.text for message in messages)

    events = event_store.list_all()
    assert len(events) == 1
    event_payload = events[0].as_dict()
    followups = event_payload["payload"]["followups"]
    assert any(item["bullet_text"] == "Fix fridge" for item in followups)

    candidate_store = InMemoryCandidateStore()
    audit_log = InMemoryAuditLogStore()
    service = ShiftReportFollowupsService(
        candidate_store=candidate_store,
        audit_log=audit_log,
    )
    service.handle_event(event_payload)
    assert candidate_store.list_all()
